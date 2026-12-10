"""Painel da equipe (/equipe/, #11): acesso, indicadores, suspensões,
divergências e contas recusadas. A lista e o perfil de usuários estão em
test_equipe_usuarios.py."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.urls import reverse

from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.financeiro.models import DivergenciaSaldo
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.financeiro.tests.factories import vender
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import Recebedor
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways.falso import GatewayFalso
from omiva.usuarios.models import Suspensao
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

PAINEL = reverse("equipe:painel")


def _equipe(*codenames, **campos):
    usuario = UsuarioFactory(is_staff=True, **campos)
    usuario.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return usuario


def _mensagens(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


class TestAcesso:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(PAINEL)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse(settings.LOGIN_URL))

    def test_quem_nao_e_da_equipe_recebe_403(self, client):
        client.force_login(UsuarioFactory())

        assert client.get(PAINEL).status_code == HTTPStatus.FORBIDDEN

    def test_permissao_sem_is_staff_nao_basta(self, client):
        usuario = UsuarioFactory()
        usuario.user_permissions.add(Permission.objects.get(codename="view_produto"))
        client.force_login(usuario)

        assert client.get(reverse("equipe:produtos")).status_code == (
            HTTPStatus.FORBIDDEN
        )

    @pytest.mark.parametrize(
        "rota",
        ["usuarios", "produtores", "produtos", "divergencias", "contas_recusadas"],
    )
    def test_cada_secao_exige_a_permissao_dela(self, client, rota):
        client.force_login(_equipe())

        assert client.get(reverse(f"equipe:{rota}")).status_code == (
            HTTPStatus.FORBIDDEN
        )

    @pytest.mark.parametrize(
        ("rota", "permissao"),
        [
            ("usuarios", "view_usuario"),
            ("produtores", "view_produtor"),
            ("produtos", "view_produto"),
            ("divergencias", "view_divergenciasaldo"),
            ("contas_recusadas", "view_contarecebimento"),
        ],
    )
    def test_com_a_permissao_abre(self, client, rota, permissao):
        client.force_login(_equipe(permissao))

        assert client.get(reverse(f"equipe:{rota}")).status_code == HTTPStatus.OK


class TestPainel:
    def test_sem_permissoes_so_o_aviso(self, client):
        client.force_login(_equipe())

        response = client.get(PAINEL)

        assert response.status_code == HTTPStatus.OK
        assert "indicadores" not in response.context
        assert response.context["pendencias"] == []
        assert "não tem permissão" in response.content.decode()

    def test_indicadores_com_view_pagamento(self, client):
        vender(ProdutoFactory(), preco="100.00")
        client.force_login(_equipe("view_pagamento"))

        response = client.get(PAINEL)

        (hoje, mes) = response.context["indicadores"]
        assert hoje[0] == "Hoje"
        assert hoje[1].vendas == 1
        assert hoje[1].faturamento_centavos == 10000  # noqa: PLR2004
        assert mes[1].vendas >= 1
        assert "R$ 100,00" in response.content.decode()

    def test_suporte_nao_ve_o_faturamento(self, client):
        vender(ProdutoFactory(), preco="100.00")
        client.force_login(_equipe("view_usuario"))

        response = client.get(PAINEL)

        assert "indicadores" not in response.context
        assert "R$ 100,00" not in response.content.decode()
        rotulos = [rotulo for rotulo, _, _ in response.context["pendencias"]]
        assert rotulos == ["Usuários suspensos"]

    def test_pendencias_contam_o_que_falta(self, client):
        DivergenciaSaldo.objects.create(
            conta=ContaRecebimentoFactory(),
            saldo_gateway_centavos=1,
            saldo_livro_centavos=2,
        )
        ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        client.force_login(_equipe("view_divergenciasaldo", "view_contarecebimento"))

        response = client.get(PAINEL)

        assert [(r, n) for r, n, _ in response.context["pendencias"]] == [
            ("Divergências de saldo a conferir", 1),
            ("Contas recusadas no gateway", 1),
        ]

    def test_link_das_taxas_so_para_superusuario(self, client):
        url = f"{reverse('core:configuracoes')}?aba=pagamentos"
        client.force_login(_equipe())
        assert url not in client.get(PAINEL).content.decode()

        client.force_login(_equipe(is_superuser=True))
        assert url in client.get(PAINEL).content.decode()


class TestSuspenderUsuario:
    def _url(self, usuario, acao="suspender"):
        return reverse(f"equipe:usuario_{acao}", args=[usuario.pk])

    def test_exige_a_permissao_de_suspender(self, client):
        client.force_login(_equipe("view_usuario"))

        response = client.get(self._url(UsuarioFactory()))

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_formulario_avisa_que_o_motivo_vai_no_email(self, client):
        client.force_login(_equipe("view_usuario", "suspender_usuario"))

        response = client.get(self._url(UsuarioFactory()))

        assert response.status_code == HTTPStatus.OK
        assert "recebe um e-mail com o motivo" in response.content.decode()

    def test_suspende_com_toast_e_volta_ao_perfil(self, client):
        alvo = UsuarioFactory()
        equipe = _equipe("view_usuario", "suspender_usuario")
        client.force_login(equipe)

        response = client.post(self._url(alvo), {"motivo": "Fraude"})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("equipe:usuario", args=[alvo.pk])
        assert f"Usuário suspenso: {alvo}." in _mensagens(response)
        alvo.refresh_from_db()
        assert not alvo.is_active
        assert Suspensao.objects.get().por == equipe

    def test_sem_motivo_volta_com_erro(self, client):
        alvo = UsuarioFactory()
        client.force_login(_equipe("view_usuario", "suspender_usuario"))

        response = client.post(self._url(alvo), {"motivo": ""})

        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].errors
        alvo.refresh_from_db()
        assert alvo.is_active

    def test_reativa_sem_motivo(self, client):
        alvo = UsuarioFactory(is_active=False)
        client.force_login(_equipe("view_usuario", "suspender_usuario"))

        response = client.post(self._url(alvo, "reativar"), {"motivo": ""})

        assert f"Usuário reativado: {alvo}." in _mensagens(response)
        alvo.refresh_from_db()
        assert alvo.is_active

    def test_staff_nao_suspende_colega(self, client):
        colega = UsuarioFactory(is_staff=True)
        client.force_login(_equipe("view_usuario", "suspender_usuario"))

        response = client.post(self._url(colega), {"motivo": "Teste"})

        assert response.status_code == HTTPStatus.FOUND
        assert "Só um superusuário suspende alguém da equipe." in _mensagens(response)
        colega.refresh_from_db()
        assert colega.is_active

    def test_ninguem_suspende_a_si_mesmo(self, client):
        equipe = _equipe("view_usuario", "suspender_usuario", is_superuser=True)
        client.force_login(equipe)

        response = client.get(self._url(equipe))

        assert response.status_code == HTTPStatus.FOUND
        assert any("a si mesmo" in m for m in _mensagens(response))

    def test_ja_suspenso_nao_mostra_o_formulario(self, client):
        alvo = UsuarioFactory(is_active=False)
        client.force_login(_equipe("view_usuario", "suspender_usuario"))

        response = client.get(self._url(alvo))

        assert response.status_code == HTTPStatus.FOUND
        assert "Nada a fazer: já está suspenso." in _mensagens(response)

    def test_perfil_mostra_o_historico_e_os_botoes(self, client):
        alvo = UsuarioFactory()
        client.force_login(_equipe("view_usuario", "suspender_usuario"))
        client.post(self._url(alvo), {"motivo": "Fraude no cartão"})

        conteudo = client.get(
            reverse("equipe:usuario", args=[alvo.pk])
        ).content.decode()

        assert "Fraude no cartão" in conteudo
        assert self._url(alvo, "reativar") in conteudo


class TestSuspenderProdutor:
    def test_suspende_pela_lista(self, client):
        produtor = ProdutorFactory()
        client.force_login(_equipe("view_produtor", "suspender_produtor"))

        lista = client.get(reverse("equipe:produtores")).content.decode()
        response = client.post(
            reverse("equipe:produtor_suspender", args=[produtor.pk]),
            {"motivo": "Chargebacks"},
        )

        assert reverse("equipe:produtor_suspender", args=[produtor.pk]) in lista
        assert response.url == reverse("equipe:produtores")
        assert f"Produtor suspenso: {produtor}." in _mensagens(response)
        produtor.refresh_from_db()
        assert produtor.suspenso

    def test_filtro_de_suspensos(self, client):
        suspenso = ProdutorFactory()
        ProdutorFactory()
        suspenso.suspender("Chargebacks")
        client.force_login(_equipe("view_produtor"))

        response = client.get(reverse("equipe:produtores"), {"situacao": "suspensos"})

        assert list(response.context["produtores"]) == [suspenso]

    def test_sem_permissao_nao_ve_os_botoes(self, client):
        produtor = ProdutorFactory()
        client.force_login(_equipe("view_produtor"))

        lista = client.get(reverse("equipe:produtores")).content.decode()

        assert reverse("equipe:produtor_suspender", args=[produtor.pk]) not in lista


class TestSuspenderProduto:
    def test_suspende_e_reativa_pela_tela_do_produto(self, client):
        produto = ProdutoFactory(nome="Curso X")
        client.force_login(_equipe("view_produto", "suspender_produto"))

        tela = client.get(reverse("equipe:produto", args=[produto.pk]))
        suspender = client.post(
            reverse("equipe:produto_suspender", args=[produto.pk]),
            {"motivo": "Plágio"},
        )
        reativar = client.post(
            reverse("equipe:produto_reativar", args=[produto.pk]), {"motivo": ""}
        )

        assert reverse("equipe:produto_suspender", args=[produto.pk]) in (
            tela.content.decode()
        )
        assert "Produto suspenso: Curso X." in _mensagens(suspender)
        assert "Produto reativado: Curso X." in _mensagens(reativar)
        assert list(produto.suspensoes.values_list("acao", flat=True)) == [
            "reativacao",
            "suspensao",
        ]

    def test_busca_pelo_nome_sem_acento(self, client):
        produto = ProdutoFactory(nome="Matemática básica")
        ProdutoFactory(nome="Português")
        client.force_login(_equipe("view_produto"))

        response = client.get(reverse("equipe:produtos"), {"q": "matematica"})

        assert list(response.context["produtos"]) == [produto]


class TestDivergencias:
    def _divergencia(self, **campos):
        return DivergenciaSaldo.objects.create(
            conta=ContaRecebimentoFactory(),
            saldo_gateway_centavos=100,
            saldo_livro_centavos=200,
            **campos,
        )

    def test_abre_nas_pendentes_e_filtra_todas(self, client):
        pendente = self._divergencia()
        conferida = self._divergencia()
        DivergenciaSaldo.objects.filter(pk=conferida.pk).update(
            conferida_em="2026-12-01T12:00:00Z", nota="ok"
        )
        client.force_login(_equipe("view_divergenciasaldo"))

        pendentes = client.get(reverse("equipe:divergencias"))
        todas = client.get(reverse("equipe:divergencias"), {"todas": "1"})

        assert list(pendentes.context["divergencias"]) == [pendente]
        assert set(todas.context["divergencias"]) == {pendente, conferida}

    def test_confere_com_a_nota_e_toast(self, client):
        divergencia = self._divergencia()
        equipe = _equipe("view_divergenciasaldo", "conferir_divergencia")
        client.force_login(equipe)

        response = client.post(
            reverse("equipe:divergencia_conferir", args=[divergencia.pk]),
            {"nota": "Estorno em trânsito"},
        )

        assert response.url == reverse("equipe:divergencias")
        assert "Divergência marcada como conferida." in _mensagens(response)
        divergencia.refresh_from_db()
        assert divergencia.conferida_por == equipe
        assert divergencia.nota == "Estorno em trânsito"

    def test_conferir_exige_a_permissao(self, client):
        divergencia = self._divergencia()
        client.force_login(_equipe("view_divergenciasaldo"))

        response = client.post(
            reverse("equipe:divergencia_conferir", args=[divergencia.pk]),
            {"nota": "x"},
        )

        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_ja_conferida_nao_confere_de_novo(self, client):
        divergencia = self._divergencia()
        DivergenciaSaldo.objects.filter(pk=divergencia.pk).update(
            conferida_em="2026-12-01T12:00:00Z", nota="ok"
        )
        client.force_login(_equipe("view_divergenciasaldo", "conferir_divergencia"))

        response = client.get(
            reverse("equipe:divergencia_conferir", args=[divergencia.pk])
        )

        assert response.status_code == HTTPStatus.FOUND
        assert "Esta divergência já foi conferida." in _mensagens(response)


class TestContasRecusadas:
    def _url(self, conta):
        return reverse("equipe:conta_consultar", args=[conta.pk])

    def test_lista_so_as_recusadas(self, client):
        recusada = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        ContaRecebimentoFactory()
        client.force_login(_equipe("view_contarecebimento", "sincronizar_conta"))

        response = client.get(reverse("equipe:contas_recusadas"))

        assert list(response.context["contas"]) == [recusada]
        assert self._url(recusada) in response.content.decode()

    def test_consultar_de_novo_atualiza(self, client, monkeypatch):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        monkeypatch.setattr(
            GatewayFalso,
            "consultar_recebedor",
            lambda self, id_recebedor: Recebedor(id_recebedor, SituacaoRecebedor.ATIVA),
        )
        client.force_login(_equipe("view_contarecebimento", "sincronizar_conta"))

        response = client.post(self._url(conta))

        assert response.url == reverse("equipe:contas_recusadas")
        assert f"A conta de {conta.usuario} agora está ativa." in _mensagens(response)
        conta.refresh_from_db()
        assert conta.situacao == SituacaoRecebedor.ATIVA

    def test_consultar_sem_mudanca(self, client):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        client.force_login(_equipe("view_contarecebimento", "sincronizar_conta"))

        response = client.post(self._url(conta))

        assert any("continua recusada" in m for m in _mensagens(response))

    def test_falha_do_gateway_vira_erro(self, client, monkeypatch):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)

        def _falha(self, id_recebedor):
            raise ConsultaFalhou

        monkeypatch.setattr(GatewayFalso, "consultar_recebedor", _falha)
        client.force_login(_equipe("view_contarecebimento", "sincronizar_conta"))

        response = client.post(self._url(conta))

        assert any("Não deu para consultar" in m for m in _mensagens(response))

    def test_get_nao_consulta(self, client):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        client.force_login(_equipe("view_contarecebimento", "sincronizar_conta"))

        assert client.get(self._url(conta)).status_code == (
            HTTPStatus.METHOD_NOT_ALLOWED
        )

    def test_consultar_exige_a_permissao(self, client):
        conta = ContaRecebimentoFactory(situacao=SituacaoRecebedor.RECUSADA)
        client.force_login(_equipe("view_contarecebimento"))

        assert client.post(self._url(conta)).status_code == HTTPStatus.FORBIDDEN
