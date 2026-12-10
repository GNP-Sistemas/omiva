"""Afiliação (#10): pedido de afiliação, decisões do produtor, vitrine,
"Minhas afiliações" e a aba "Afiliados" do produto."""

from __future__ import annotations

from decimal import Decimal
from http import HTTPStatus

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.afiliados import services
from omiva.afiliados.models import Afiliacao
from omiva.afiliados.models import Clique
from omiva.afiliados.tests.factories import AfiliacaoFactory
from omiva.afiliados.tests.factories import tornar_recebedor
from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.services import recebedores_sem_conta
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

Status = Afiliacao.Status
Modo = Produto.Afiliacao


def _mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def afiliado():
    return tornar_recebedor(UsuarioFactory(nome_completo="Ana Afiliada"))


@pytest.fixture
def produto():
    return ProdutoFactory(nome="Curso X", afiliacao=Modo.APROVACAO)


class TestSolicitarAfiliacao:
    def test_aberta_aprova_na_hora_sem_email(
        self, afiliado, produto, mailoutbox, django_capture_on_commit_callbacks
    ):
        produto.afiliacao = Modo.ABERTA
        produto.save()

        with django_capture_on_commit_callbacks(execute=True):
            afiliacao = services.solicitar_afiliacao(afiliado, produto)

        assert afiliacao.status == Status.APROVADA
        assert afiliacao.decidida_em is not None
        assert len(afiliacao.codigo) == 10
        assert mailoutbox == []

    def test_com_aprovacao_fica_pendente_e_avisa_o_produtor(
        self, afiliado, produto, mailoutbox, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            afiliacao = services.solicitar_afiliacao(afiliado, produto)

        assert afiliacao.status == Status.PENDENTE
        (email,) = mailoutbox
        assert email.to == [produto.produtor.usuario.email]
        assert "Pedido de afiliação a Curso X" in email.subject
        assert "Ana Afiliada pediu para se afiliar a Curso X" in email.body
        assert f"/produtor/afiliados/produtos/{produto.pk}/" in email.body

    def test_produto_proprio_e_recusado(self, produto):
        dono = produto.produtor.usuario
        tornar_recebedor(dono, conta=False)

        with pytest.raises(services.AfiliacaoNaoPermitida, match="próprio produto"):
            services.solicitar_afiliacao(dono, produto)

    @pytest.mark.parametrize(
        "mudanca",
        [
            {"afiliacao": Modo.FECHADA},
            {"publicado": False},
            {"preco": Decimal("0.00")},
        ],
    )
    def test_produto_fechado_ou_fora_de_venda(self, afiliado, produto, mudanca):
        Produto.objects.filter(pk=produto.pk).update(**mudanca)
        produto.refresh_from_db()

        with pytest.raises(services.AfiliacaoNaoPermitida, match="não está aceitando"):
            services.solicitar_afiliacao(afiliado, produto)

    def test_sem_dados_de_recebimento(self, produto):
        with pytest.raises(services.SemDadosDeRecebimento):
            services.solicitar_afiliacao(UsuarioFactory(), produto)

    def test_conta_ainda_nao_criada(self, produto):
        usuario = tornar_recebedor(UsuarioFactory(), conta=False)

        with pytest.raises(services.AfiliacaoNaoPermitida, match="sendo criada"):
            services.solicitar_afiliacao(usuario, produto)

    def test_conta_recusada(self, produto):
        usuario = tornar_recebedor(
            UsuarioFactory(), situacao=SituacaoRecebedor.RECUSADA
        )

        with pytest.raises(services.AfiliacaoNaoPermitida, match="não foi aprovada"):
            services.solicitar_afiliacao(usuario, produto)

    def test_conta_em_verificacao_pode_se_afiliar(self, produto):
        usuario = tornar_recebedor(
            UsuarioFactory(), situacao=SituacaoRecebedor.PENDENTE
        )

        assert services.solicitar_afiliacao(usuario, produto).status == Status.PENDENTE

    def test_segunda_vez_e_recusada(self, afiliado, produto):
        services.solicitar_afiliacao(afiliado, produto)

        with pytest.raises(services.AfiliacaoNaoPermitida, match="aguardando"):
            services.solicitar_afiliacao(afiliado, produto)


class TestDecidir:
    def test_aprovar_pendente_avisa_o_afiliado_com_o_link(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        afiliacao = AfiliacaoFactory(status=Status.PENDENTE)

        with django_capture_on_commit_callbacks(execute=True):
            services.decidir(afiliacao, Status.APROVADA)

        assert afiliacao.status == Status.APROVADA
        (email,) = mailoutbox
        assert email.to == [afiliacao.usuario.email]
        assert "aprovada" in email.subject
        assert f"/a/{afiliacao.codigo}/" in email.body

    def test_recusar_pendente_avisa_o_afiliado(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        afiliacao = AfiliacaoFactory(status=Status.PENDENTE)

        with django_capture_on_commit_callbacks(execute=True):
            services.decidir(afiliacao, Status.RECUSADA)

        (email,) = mailoutbox
        assert "recusada" in email.subject
        assert "/afiliados/" in email.body

    def test_revogar_aprovada_nao_manda_email(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        afiliacao = AfiliacaoFactory()

        with django_capture_on_commit_callbacks(execute=True):
            services.decidir(afiliacao, Status.REVOGADA)

        assert afiliacao.status == Status.REVOGADA
        assert mailoutbox == []

    @pytest.mark.parametrize("de", [Status.RECUSADA, Status.REVOGADA])
    def test_aprovar_de_novo_recusada_ou_revogada(self, de):
        afiliacao = AfiliacaoFactory(status=de)

        services.decidir(afiliacao, Status.APROVADA)

        assert afiliacao.status == Status.APROVADA

    @pytest.mark.parametrize(
        ("de", "para"),
        [
            (Status.APROVADA, Status.APROVADA),
            (Status.APROVADA, Status.RECUSADA),
            (Status.PENDENTE, Status.REVOGADA),
            (Status.REVOGADA, Status.RECUSADA),
        ],
    )
    def test_transicoes_invalidas(self, de, para):
        afiliacao = AfiliacaoFactory(status=de)

        with pytest.raises(services.AfiliacaoNaoPermitida):
            services.decidir(afiliacao, para)

    def test_email_nao_sai_se_a_decisao_mudou(
        self, mailoutbox, django_capture_on_commit_callbacks
    ):
        afiliacao = AfiliacaoFactory(status=Status.PENDENTE)

        with django_capture_on_commit_callbacks() as callbacks:
            services.decidir(afiliacao, Status.APROVADA)
        services.decidir(afiliacao, Status.REVOGADA)
        for callback in callbacks:
            callback()

        assert mailoutbox == []


class TestVitrine:
    def test_lista_so_os_elegiveis(self, afiliado):
        aberto = ProdutoFactory(nome="Aberto", afiliacao=Modo.ABERTA)
        aprovacao = ProdutoFactory(nome="Com aprovação", afiliacao=Modo.APROVACAO)
        ProdutoFactory(nome="Fechado", afiliacao=Modo.FECHADA)
        ProdutoFactory(nome="Rascunho", afiliacao=Modo.ABERTA, publicado=False)
        ProdutoFactory(
            nome="Sem conta",
            afiliacao=Modo.ABERTA,
            produtor=ProdutorFactory(conta_recebimento=False),
        )
        ProdutoFactory(
            nome="Meu",
            afiliacao=Modo.ABERTA,
            produtor=ProdutorFactory(usuario=afiliado, conta_recebimento=False),
        )

        nomes = {p.nome for p in services.vitrine(afiliado)}

        assert nomes == {aberto.nome, aprovacao.nome}

    def test_marca_o_status_da_minha_afiliacao_e_busca(self, afiliado):
        meu = AfiliacaoFactory(usuario=afiliado, recebedor=False).produto
        ProdutoFactory(nome="Outro", afiliacao=Modo.ABERTA)

        produtos = {p.nome: p.status_afiliacao for p in services.vitrine(afiliado)}
        assert produtos == {meu.nome: Status.APROVADA, "Outro": None}
        assert [p.nome for p in services.vitrine(afiliado, "outro")] == ["Outro"]

    def test_pagina_mostra_comissao_e_estimativa(self, client, afiliado):
        ProdutoFactory(nome="Curso Y", afiliacao=Modo.ABERTA, comissao_afiliado=50)
        client.force_login(afiliado)

        response = client.get(reverse("afiliados:vitrine"))

        assert response.status_code == HTTPStatus.OK
        assert "Curso Y" in response.text
        assert "50%" in response.text
        assert "cerca de R$ 44,05" in response.text
        assert "Afiliar-me" in response.text

    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(reverse("afiliados:vitrine"))

        assert response.status_code == HTTPStatus.FOUND
        assert "/contas/" in response.url


class TestAfiliarView:
    def test_afilia_e_vai_para_minhas_afiliacoes(self, client, afiliado, produto):
        client.force_login(afiliado)

        response = client.post(reverse("afiliados:afiliar", args=[produto.pk]))

        assert response.url == reverse("afiliados:minhas")
        assert Afiliacao.objects.get().status == Status.PENDENTE
        assert _mensagens(response) == [
            ("success", 'Pedido de afiliação a "Curso X" enviado ao produtor.')
        ]

    def test_sem_dados_vai_preencher_e_volta_para_a_vitrine(self, client, produto):
        client.force_login(UsuarioFactory())

        response = client.post(reverse("afiliados:afiliar", args=[produto.pk]))

        assert response.url == "/meu-perfil/recebimento/?next=%2Fafiliados%2F"
        assert not Afiliacao.objects.exists()

    def test_recusa_volta_para_a_vitrine_com_o_motivo(self, client, produto):
        dono = produto.produtor.usuario
        client.force_login(dono)

        response = client.post(reverse("afiliados:afiliar", args=[produto.pk]))

        assert response.url == reverse("afiliados:vitrine")
        assert _mensagens(response) == [
            ("danger", "Você não pode se afiliar ao seu próprio produto.")
        ]

    def test_get_nao_e_aceito(self, client, afiliado, produto):
        client.force_login(afiliado)

        response = client.get(reverse("afiliados:afiliar", args=[produto.pk]))

        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


class TestMinhasAfiliacoes:
    def test_mostra_o_link_so_da_aprovada_e_os_cliques(self, client):
        aprovada = AfiliacaoFactory()
        Clique.objects.create(afiliacao=aprovada)
        Clique.objects.create(afiliacao=aprovada)
        pendente = AfiliacaoFactory(
            usuario=aprovada.usuario, status=Status.PENDENTE, recebedor=False
        )
        AfiliacaoFactory(status=Status.APROVADA)  # de outra pessoa
        client.force_login(aprovada.usuario)

        response = client.get(reverse("afiliados:minhas"))

        assert list(response.context["afiliacoes"]) == [pendente, aprovada]
        assert f"/a/{aprovada.codigo}/" in response.text
        assert f"/a/{pendente.codigo}/" not in response.text
        assert "2 cliques" in response.text
        assert 'data-copiar="#link-' in response.text


class TestAbaAfiliadosDoProdutor:
    def _url(self, produto):
        return reverse("produtor_afiliados:produto", args=[produto.pk])

    def test_produto_de_outro_produtor_da_404(self, client, produto):
        client.force_login(ProdutorFactory().usuario)

        assert client.get(self._url(produto)).status_code == HTTPStatus.NOT_FOUND

    def test_lista_por_situacao_com_cliques_e_vendas(self, client, produto):
        pendente = AfiliacaoFactory(produto=produto, status=Status.PENDENTE)
        aprovada = AfiliacaoFactory(produto=produto)
        revogada = AfiliacaoFactory(produto=produto, status=Status.REVOGADA)
        Clique.objects.create(afiliacao=aprovada)
        client.force_login(produto.produtor.usuario)

        response = client.get(self._url(produto))

        assert response.context["pendentes"] == [pendente]
        assert response.context["aprovadas"] == [aprovada]
        assert response.context["encerradas"] == [revogada]
        assert response.context["aprovadas"][0].total_cliques == 1
        assert response.context["aprovadas"][0].total_vendas == 0

    def test_salva_a_configuracao(self, client, produto):
        client.force_login(produto.produtor.usuario)

        response = client.post(
            self._url(produto),
            {
                "afiliacao": Modo.ABERTA,
                "comissao_afiliado": "30",
                "cookie_afiliado_dias": "90",
                "url_pagina_vendas": "https://vendas.example/curso",
            },
        )

        produto.refresh_from_db()
        assert produto.afiliacao == Modo.ABERTA
        assert produto.comissao_afiliado == 30
        assert produto.cookie_afiliado_dias == 90
        assert produto.url_pagina_vendas == "https://vendas.example/curso"
        assert _mensagens(response) == [
            ("success", 'Afiliação de "Curso X" atualizada.')
        ]

    @pytest.mark.parametrize(
        ("campo", "valor"),
        [
            ("comissao_afiliado", "0"),
            ("comissao_afiliado", "81"),
            ("cookie_afiliado_dias", "0"),
            ("cookie_afiliado_dias", "181"),
            ("url_pagina_vendas", "http://vendas.example/"),
        ],
    )
    def test_recusa_valores_fora_da_faixa(self, client, produto, campo, valor):
        client.force_login(produto.produtor.usuario)
        dados = {
            "afiliacao": Modo.ABERTA,
            "comissao_afiliado": "50",
            "cookie_afiliado_dias": "60",
            "url_pagina_vendas": "",
            campo: valor,
        }

        response = client.post(self._url(produto), dados)

        assert response.status_code == HTTPStatus.OK
        assert campo in response.context["form"].errors

    def test_produtor_aprova_e_revoga(self, client, produto):
        afiliacao = AfiliacaoFactory(produto=produto, status=Status.PENDENTE)
        client.force_login(produto.produtor.usuario)

        response = client.post(
            reverse("produtor_afiliados:aprovar", args=[afiliacao.pk])
        )
        assert response.url == self._url(produto)
        afiliacao.refresh_from_db()
        assert afiliacao.status == Status.APROVADA

        response = client.post(
            reverse("produtor_afiliados:revogar", args=[afiliacao.pk])
        )
        afiliacao.refresh_from_db()
        assert afiliacao.status == Status.REVOGADA
        assert "As vendas já fechadas continuam dele." in _mensagens(response)[-1][1]

    def test_transicao_invalida_vira_mensagem_de_erro(self, client, produto):
        afiliacao = AfiliacaoFactory(produto=produto)
        client.force_login(produto.produtor.usuario)

        response = client.post(
            reverse("produtor_afiliados:recusar", args=[afiliacao.pk])
        )

        assert _mensagens(response)[0][0] == "danger"
        afiliacao.refresh_from_db()
        assert afiliacao.status == Status.APROVADA

    def test_afiliacao_de_outro_produtor_da_404(self, client, produto):
        afiliacao = AfiliacaoFactory(status=Status.PENDENTE)
        client.force_login(produto.produtor.usuario)

        response = client.post(
            reverse("produtor_afiliados:aprovar", args=[afiliacao.pk])
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_pagina_do_produto_leva_a_aba(self, client, produto):
        client.force_login(produto.produtor.usuario)

        response = client.get(reverse("produtor:produto", args=[produto.pk]))

        assert self._url(produto) in response.text


class TestContasNaTrocaDeGateway:
    def test_inclui_afiliados_aprovados_com_dados(self):
        aprovada = AfiliacaoFactory()
        pendente = AfiliacaoFactory(status=Status.PENDENTE)
        sem_dados = AfiliacaoFactory(recebedor=False)
        produtor_sem_conta = ProdutorFactory(conta_recebimento=False)

        ids = recebedores_sem_conta("outro")

        assert aprovada.usuario_id in ids
        assert pendente.usuario_id not in ids
        assert sem_dados.usuario_id not in ids
        assert produtor_sem_conta.usuario_id in ids
        assert aprovada.usuario_id not in recebedores_sem_conta("falso")

    def test_task_cria_a_conta_do_afiliado(self):
        from omiva.financeiro.tasks import criar_contas_do_gateway

        afiliacao = AfiliacaoFactory()
        ContaRecebimento.objects.filter(usuario=afiliacao.usuario).delete()

        criar_contas_do_gateway.delay("falso").get()

        assert ContaRecebimento.objects.filter(usuario=afiliacao.usuario).exists()
