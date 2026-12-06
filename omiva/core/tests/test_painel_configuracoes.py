from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.messages import get_messages
from django.forms.models import model_to_dict
from django.urls import reverse
from django_celery_beat.models import IntervalSchedule
from django_celery_beat.models import PeriodicTask
from django_celery_beat.models import PeriodicTasks

from omiva.core import configuracoes
from omiva.core.configuracoes import Tarefa
from omiva.core.configuracoes import _intervalo_legivel
from omiva.core.models import ConfiguracaoSistema
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = reverse("core:configuracoes")


@pytest.fixture
def superusuario(client):
    usuario = UsuarioFactory(is_staff=True, is_superuser=True)
    client.force_login(usuario)
    return usuario


def mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


def dados_sistema(**alteracoes):
    """POST da aba Sistema com os valores atuais, trocando só `alteracoes`."""
    dados = model_to_dict(ConfiguracaoSistema.carregar(), exclude=["id"])
    dados.update(alteracoes)
    return {"aba": "sistema", **{f"sistema-{c}": v for c, v in dados.items()}}


def dados_vendas(**alteracoes):
    dados = {
        "aba": "vendas",
        "vendas-cupom_reserva_checkout_minutos": 30,
        "vendas-cupom_reserva_pendente_horas": 24,
        "vendas-pedido_prazo_pagamento_horas": 24,
        "vendas-preco_minimo_produto": "5.00",
        "vendas-primeiro_acesso_validade_dias": 7,
    }
    dados.update({f"vendas-{campo}": valor for campo, valor in alteracoes.items()})
    return dados


class TestAcesso:
    def test_anonimo_vai_para_o_login_no_get_e_no_post(self, client):
        get = client.get(URL)
        post = client.post(URL, {"aba": "sistema", "sistema-nome_sistema": "X"})

        assert get.status_code == HTTPStatus.FOUND
        assert reverse("account_login") in get.url
        assert post.status_code == HTTPStatus.FOUND
        assert ConfiguracaoSistema.carregar().nome_sistema == "Omiva"

    @pytest.mark.parametrize("is_staff", [True, False])
    def test_nao_superusuario_recebe_403_no_get_e_no_post(self, client, is_staff):
        client.force_login(UsuarioFactory(is_staff=is_staff, is_superuser=False))

        get = client.get(URL)
        post = client.post(URL, {"aba": "sistema", "sistema-nome_sistema": "X"})

        assert get.status_code == HTTPStatus.FORBIDDEN
        assert post.status_code == HTTPStatus.FORBIDDEN
        assert ConfiguracaoSistema.carregar().nome_sistema == "Omiva"

    def test_link_do_painel_so_aparece_para_superusuario(self, client):
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=False))
        staff = client.get(reverse("paginas:home"))
        client.force_login(UsuarioFactory(is_staff=True, is_superuser=True))
        superusuario = client.get(reverse("paginas:home"))

        assert URL not in staff.content.decode()
        assert URL in superusuario.content.decode()


class TestPainel:
    def test_abas_na_ordem_e_primeira_selecionada(self, client, superusuario):
        response = client.get(URL)

        slugs = [item["aba"].slug for item in response.context["abas"]]
        assert response.status_code == HTTPStatus.OK
        assert slugs[:5] == ["sistema", "vendas", "pagamentos", "conteudos", "tarefas"]
        assert response.context["abas"][0]["ativa"]

    def test_aba_da_url_fica_selecionada(self, client, superusuario):
        response = client.get(URL, {"aba": "vendas"})

        ativas = [
            item["aba"].slug for item in response.context["abas"] if item["ativa"]
        ]
        assert ativas == ["vendas"]

    def test_banco_vazio_cria_os_defaults_sem_duplicar(self, client, superusuario):
        client.get(URL)
        client.get(URL)

        assert ConfiguracaoSistema.objects.count() == 1
        assert ConfiguracaoVendas.objects.count() == 1

    def test_aba_desconhecida_no_post_da_404(self, client, superusuario):
        response = client.post(URL, {"aba": "inexistente"})

        assert response.status_code == HTTPStatus.NOT_FOUND


class TestAbaSistema:
    def test_salvar_altera_o_nome_exibido_e_nao_mexe_nas_outras_abas(
        self, client, superusuario
    ):
        vendas_antes = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas

        response = client.post(
            URL, dados_sistema(nome_sistema="Escola Nova"), follow=True
        )

        assert response.redirect_chain[-1][0] == f"{URL}?aba=sistema"
        assert ConfiguracaoSistema.carregar().nome_sistema == "Escola Nova"
        assert (
            ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas == vendas_antes
        )
        assert "Escola Nova" in response.content.decode()
        assert mensagens(response) == [
            ("success", "Configurações de sistema atualizadas.")
        ]

    def test_registra_a_alteracao_no_log_do_admin(self, client, superusuario):
        client.post(URL, dados_sistema(nome_sistema="Escola Nova"))

        log = LogEntry.objects.get()
        assert log.user == superusuario
        assert log.object_id == "1"
        assert "Nome do sistema" in log.get_change_message()

    def test_salvar_sem_alterar_nada_nao_registra_log(self, client, superusuario):
        client.post(URL, dados_sistema())

        assert not LogEntry.objects.exists()

    def test_cor_principal_usa_o_seletor_de_cor(self, client, superusuario):
        response = client.get(URL)

        assert 'type="color"' in response.content.decode()

    @pytest.mark.parametrize(
        "cor", ["red", "#12345", "#1234567", "#123456; }</style>", "#12345g"]
    )
    def test_rejeita_cor_fora_do_formato_hexadecimal(self, client, superusuario, cor):
        response = client.post(URL, dados_sistema(cor_primaria=cor))

        ativa = next(item for item in response.context["abas"] if item["ativa"])
        assert response.status_code == HTTPStatus.OK
        assert "cor_primaria" in ativa["form"].errors
        assert ConfiguracaoSistema.carregar().cor_primaria == "#4c1d95"
        assert not LogEntry.objects.exists()

    def test_alterar_cor_e_textos_muda_home_login_e_rodape(self, client, superusuario):
        client.post(
            URL,
            dados_sistema(
                cor_primaria="#0a5c36",
                login_titulo="Titulo do login",
                login_subtitulo="Subtitulo do login",
                home_titulo="Titulo da home",
                home_subtitulo="Subtitulo da home",
                rodape_descricao="Descricao do rodape",
                email_contato="fale@escola.com.br",
                rodape_direitos="Direitos da escola.",
            ),
        )

        home = client.get(reverse("paginas:home")).content.decode()
        client.logout()
        login = client.get(reverse("account_login")).content.decode()

        assert "--brand-color: #0a5c36;" in home
        assert "Titulo da home" in home
        assert "Subtitulo da home" in home
        assert "Descricao do rodape" in home
        assert 'href="mailto:fale@escola.com.br"' in home
        assert "Direitos da escola." in home
        assert "Titulo do login" in login
        assert "Subtitulo do login" in login
        assert "--brand-color: #0a5c36;" in login


class TestAbaVendas:
    def test_salvar_atualiza_o_registro_unico(self, client, superusuario):
        response = client.post(
            URL,
            dados_vendas(
                cupom_reserva_pendente_horas=72, pedido_prazo_pagamento_horas=48
            ),
        )

        configuracao = ConfiguracaoVendas.carregar()
        assert response.status_code == HTTPStatus.FOUND
        assert configuracao.cupom_reserva_pendente_horas == 72
        assert configuracao.pedido_prazo_pagamento_horas == 48
        assert ConfiguracaoVendas.objects.count() == 1
        assert mensagens(response) == [
            ("success", "Configurações de vendas atualizadas.")
        ]

    def test_rejeita_prazo_de_pagamento_zerado_na_propria_aba(
        self, client, superusuario
    ):
        response = client.post(URL, dados_vendas(pedido_prazo_pagamento_horas=0))

        ativa = next(item for item in response.context["abas"] if item["ativa"])
        assert response.status_code == HTTPStatus.OK
        assert ativa["aba"].slug == "vendas"
        assert "pedido_prazo_pagamento_horas" in ativa["form"].errors
        assert ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas == 24
        assert not LogEntry.objects.exists()
        assert mensagens(response) == [
            ("danger", "Corrija os erros indicados no formulário.")
        ]


@pytest.fixture
def tarefas(monkeypatch):
    """Duas tarefas registradas que dividem o mesmo IntervalSchedule, e uma
    terceira fora do registro."""
    monkeypatch.setattr(
        configuracoes,
        "_tarefas",
        {
            "teste-a": Tarefa("teste-a", "Tarefa A", "Faz A."),
            "teste-b": Tarefa("teste-b", "Tarefa B", "Faz B."),
        },
    )
    intervalo, _ = IntervalSchedule.objects.get_or_create(
        every=10, period=IntervalSchedule.MINUTES
    )
    return {
        nome: PeriodicTask.objects.create(
            name=nome, task=f"tasks.{nome}", interval=intervalo, args="[1]"
        )
        for nome in ["teste-a", "teste-b", "teste-fora"]
    }


def dados_tarefas(tarefas, total=2, **por_tarefa):
    """POST da aba Tarefas com as tarefas A e B; `por_tarefa` sobrescreve os
    campos de uma delas (ex.: a={"intervalo": 2, "unidade": "hours"})."""
    dados = {
        "aba": "tarefas",
        "tarefas-TOTAL_FORMS": total,
        "tarefas-INITIAL_FORMS": 2,
        "tarefas-MIN_NUM_FORMS": 0,
        "tarefas-MAX_NUM_FORMS": 1000,
    }
    for i, nome in enumerate(["teste-a", "teste-b"]):
        campos = {
            "id": tarefas[nome].pk,
            "intervalo": 10,
            "unidade": IntervalSchedule.MINUTES,
            "enabled": "on",
        }
        campos.update(por_tarefa.get(nome.removeprefix("teste-"), {}))
        dados.update(
            {f"tarefas-{i}-{campo}": v for campo, v in campos.items() if v is not None}
        )
    return dados


class TestAbaTarefas:
    def test_lista_so_as_tarefas_registradas_com_nome_amigavel(
        self, client, superusuario, tarefas
    ):
        response = client.get(URL, {"aba": "tarefas"})

        formset = next(
            item["form"]
            for item in response.context["abas"]
            if item["aba"].slug == "tarefas"
        )
        assert [form.tarefa.titulo for form in formset] == ["Tarefa A", "Tarefa B"]
        assert "Faz A." in response.content.decode()
        assert "tasks.teste-a" not in response.content.decode()

    def test_alterar_intervalo_atualiza_a_tarefa_e_avisa_o_beat(
        self, client, superusuario, tarefas
    ):
        antes = PeriodicTasks.last_change()

        response = client.post(
            URL, dados_tarefas(tarefas, a={"intervalo": 2, "unidade": "hours"})
        )

        tarefa_a = PeriodicTask.objects.get(name="teste-a")
        tarefa_b = PeriodicTask.objects.get(name="teste-b")
        assert response.status_code == HTTPStatus.FOUND
        assert tarefa_a.interval.schedule.run_every == timedelta(hours=2)
        # O IntervalSchedule era compartilhado: a outra tarefa não muda.
        assert tarefa_b.interval.schedule.run_every == timedelta(minutes=10)
        assert antes is None or PeriodicTasks.last_change() > antes
        assert LogEntry.objects.get().object_id == str(tarefa_a.pk)

    def test_desativar_tarefa(self, client, superusuario, tarefas):
        response = client.post(URL, dados_tarefas(tarefas, b={"enabled": None}))

        assert PeriodicTask.objects.get(name="teste-a").enabled
        assert not PeriodicTask.objects.get(name="teste-b").enabled
        assert mensagens(response) == [
            ("success", "Configurações de tarefas atualizadas.")
        ]

    def test_rejeita_intervalo_zero_na_propria_aba(self, client, superusuario, tarefas):
        response = client.post(URL, dados_tarefas(tarefas, a={"intervalo": 0}))

        ativa = next(item for item in response.context["abas"] if item["ativa"])
        assert response.status_code == HTTPStatus.OK
        assert ativa["aba"].slug == "tarefas"
        assert not ativa["form"].is_valid()
        tarefa_a = PeriodicTask.objects.get(name="teste-a")
        assert tarefa_a.interval.schedule.run_every == timedelta(minutes=10)
        assert mensagens(response) == [
            ("danger", "Corrija os erros indicados no formulário.")
        ]

    def test_nao_altera_task_nem_argumentos(self, client, superusuario, tarefas):
        dados = dados_tarefas(tarefas, a={"intervalo": 5})
        dados["tarefas-0-task"] = "outra.task"
        dados["tarefas-0-args"] = "[2]"

        client.post(URL, dados)

        tarefa_a = PeriodicTask.objects.get(name="teste-a")
        assert tarefa_a.task == "tasks.teste-a"
        assert tarefa_a.args == "[1]"

    def test_forms_extras_no_post_nao_criam_tarefas(
        self, client, superusuario, tarefas
    ):
        dados = dados_tarefas(tarefas, total=3)
        dados.update(
            {
                "tarefas-2-name": "nova",
                "tarefas-2-intervalo": 1,
                "tarefas-2-unidade": IntervalSchedule.MINUTES,
                "tarefas-2-enabled": "on",
            }
        )

        antes = PeriodicTask.objects.count()

        client.post(URL, dados)

        assert not PeriodicTask.objects.filter(name="nova").exists()
        assert PeriodicTask.objects.count() == antes

    def test_nao_edita_tarefa_fora_do_registro(self, client, superusuario, tarefas):
        dados = dados_tarefas(tarefas)
        dados["tarefas-0-id"] = tarefas["teste-fora"].pk
        dados["tarefas-0-enabled"] = ""

        response = client.post(URL, dados)

        assert response.status_code == HTTPStatus.OK
        assert PeriodicTask.objects.get(name="teste-fora").enabled

    def test_tarefas_de_pagamentos_estao_registradas_e_agendadas(self):
        registradas = [
            nome for nome in configuracoes._tarefas if nome.startswith("pagamentos-")
        ]

        assert len(registradas) == 3
        assert PeriodicTask.objects.filter(
            name__in=registradas, interval__isnull=False
        ).count() == len(registradas)


@pytest.mark.parametrize(
    ("duracao", "esperado"),
    [
        (timedelta(days=1), (1, IntervalSchedule.DAYS)),
        (timedelta(hours=4), (4, IntervalSchedule.HOURS)),
        (timedelta(minutes=90), (90, IntervalSchedule.MINUTES)),
        (timedelta(seconds=30), (1, IntervalSchedule.MINUTES)),
    ],
)
def test_intervalo_legivel_usa_a_maior_unidade_exata(duracao, esperado):
    assert _intervalo_legivel(duracao) == esperado
