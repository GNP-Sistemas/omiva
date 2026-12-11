"""Issue #3: "Quero vender" ativa o papel de produtor com os dados cadastrais
do recebedor (pessoa física ou jurídica)."""

from __future__ import annotations

from datetime import date
from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus

import pytest
from allauth.account.models import EmailAddress
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.models import ContaRecebimento
from omiva.usuarios.forms import DadosCadastraisForm
from omiva.usuarios.forms import SocioAdministradorForm
from omiva.usuarios.forms import idade
from omiva.usuarios.models import DadosCadastrais
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import SocioAdministrador
from omiva.usuarios.tests.factories import DadosCadastraisFactory
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory

pytestmark = pytest.mark.django_db

URL = "/meu-perfil/vender/"
URL_DADOS_PRODUTOR = "/produtor/dados/"
URL_RECEBIMENTO = "/afiliados/recebimento/"
CPF = "529.982.247-25"
CNPJ = "11.222.333/0001-81"

ENDERECO = {
    "cep": "01310-100",
    "logradouro": "Avenida Paulista",
    "numero": "1000",
    "complemento": "",
    "bairro": "Bela Vista",
    "cidade": "São Paulo",
    "uf": "SP",
    "ponto_referencia": "",
}
DADOS_PF = {
    "tipo_pessoa": "PF",
    "cpf": CPF,
    "nome_completo": "Maria da Silva",
    "data_nascimento": "1990-05-20",
    "renda_mensal": "5000.00",
    "ocupacao": "Professora",
    "telefone": "(11) 98765-4321",
    **ENDERECO,
}
DADOS_PJ = {
    "tipo_pessoa": "PJ",
    "nome_completo": "Maria da Silva",
    "cnpj": CNPJ,
    "razao_social": "Maria Cursos LTDA",
    "nome_fantasia": "Maria Cursos",
    "tipo_empresa": "LTDA",
    "data_fundacao": "2020-01-10",
    "faturamento_anual": "120000.00",
    "telefone": "1133334444",
    **ENDERECO,
}
DADOS_SOCIO = {
    "nome": "Maria da Silva",
    "cpf": "111.444.777-35",
    "email": "maria@exemplo.test",
    "telefone": "11987654321",
    "data_nascimento": "1985-03-02",
    "renda_mensal": "8000.00",
    "ocupacao": "Empresária",
    **ENDERECO,
    "representante_legal": "on",
}


def com_prefixo(dados: dict, prefixo: str = "socio") -> dict:
    return {f"{prefixo}-{campo}": valor for campo, valor in dados.items()}


def anos_atras(anos: int, dias: int = 0) -> str:
    hoje = timezone.localdate()
    return (hoje.replace(year=hoje.year - anos) + timedelta(days=dias)).isoformat()


def mensagens(response):
    return [(m.level_tag, str(m)) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def verificado(user):
    EmailAddress.objects.create(
        user=user, email=user.email, verified=True, primary=True
    )
    return user


@pytest.fixture
def logado(client, verificado):
    client.force_login(verificado)
    return client


class TestIdade:
    @pytest.mark.parametrize(
        ("nascimento", "esperada"),
        [
            (date(2008, 12, 1), 18),  # aniversário hoje
            (date(2008, 12, 2), 17),  # aniversário amanhã
            (date(2008, 11, 30), 18),
        ],
    )
    def test_conta_o_aniversario(self, nascimento, esperada):
        assert idade(nascimento, date(2026, 12, 1)) == esperada


class TestFormPessoaFisica:
    def test_valido_normaliza_documento_telefone_e_cep(self):
        form = DadosCadastraisForm(DADOS_PF)

        assert form.is_valid(), form.errors
        assert form.instance.documento == "52998224725"
        assert form.cleaned_data["telefone"] == "11987654321"
        assert form.cleaned_data["cep"] == "01310100"

    @pytest.mark.parametrize(
        "campo", ["cpf", "nome_completo", "data_nascimento", "renda_mensal", "ocupacao"]
    )
    def test_campos_de_pf_obrigatorios(self, campo):
        form = DadosCadastraisForm({**DADOS_PF, campo: ""})

        assert not form.is_valid()
        assert campo in form.errors

    def test_nao_exige_campos_de_pj(self):
        form = DadosCadastraisForm(DADOS_PF)

        assert form.is_valid(), form.errors

    def test_apaga_campos_de_pj_enviados(self):
        form = DadosCadastraisForm({**DADOS_PF, "razao_social": "Sobra", "cnpj": CNPJ})

        assert form.is_valid(), form.errors
        assert form.cleaned_data["razao_social"] == ""
        assert form.instance.documento == "52998224725"

    def test_cpf_invalido(self):
        form = DadosCadastraisForm({**DADOS_PF, "cpf": "529.982.247-24"})

        assert not form.is_valid()
        assert form.errors["cpf"] == ["CPF inválido."]

    def test_cpf_de_outra_conta(self):
        DadosCadastraisFactory(documento="52998224725")

        form = DadosCadastraisForm(DADOS_PF)

        assert not form.is_valid()
        assert "já está cadastrado" in form.errors["cpf"][0]

    def test_o_proprio_cpf_nao_conta_como_duplicado(self):
        dados = DadosCadastraisFactory(documento="52998224725")

        form = DadosCadastraisForm(DADOS_PF, instance=dados)

        assert form.is_valid(), form.errors

    def test_menor_de_18_anos(self):
        form = DadosCadastraisForm({**DADOS_PF, "data_nascimento": anos_atras(18, 1)})

        assert not form.is_valid()
        assert "18 anos" in form.errors["data_nascimento"][0]

    def test_18_anos_completos_hoje(self):
        form = DadosCadastraisForm({**DADOS_PF, "data_nascimento": anos_atras(18)})

        assert form.is_valid(), form.errors

    def test_renda_precisa_ser_positiva(self):
        form = DadosCadastraisForm({**DADOS_PF, "renda_mensal": "0"})

        assert not form.is_valid()
        assert "renda_mensal" in form.errors

    @pytest.mark.parametrize(
        ("campo", "valor"),
        [("telefone", "98765-4321"), ("telefone", "119876543210"), ("cep", "0131010")],
    )
    def test_telefone_e_cep_com_tamanho_errado(self, campo, valor):
        form = DadosCadastraisForm({**DADOS_PF, campo: valor})

        assert not form.is_valid()
        assert campo in form.errors

    def test_preenche_cpf_ao_editar(self):
        dados = DadosCadastraisFactory(documento="52998224725")

        form = DadosCadastraisForm(instance=dados)

        assert form.fields["cpf"].initial == "52998224725"
        assert form.fields["cnpj"].initial is None


@pytest.mark.parametrize(
    ("form_class", "campo", "mascara"),
    [
        (DadosCadastraisForm, "cpf", "cpf"),
        (DadosCadastraisForm, "cnpj", "cnpj"),
        (DadosCadastraisForm, "cep", "cep"),
        (DadosCadastraisForm, "telefone", "telefone"),
        (SocioAdministradorForm, "cpf", "cpf"),
        (SocioAdministradorForm, "cep", "cep"),
        (SocioAdministradorForm, "telefone", "telefone"),
    ],
)
def test_campos_com_mascara(form_class, campo, mascara):
    """O base.js formata os campos com `data-mascara`."""
    assert f'data-mascara="{mascara}"' in str(form_class()[campo])


class TestFormPessoaJuridica:
    def test_valido(self):
        form = DadosCadastraisForm(DADOS_PJ)

        assert form.is_valid(), form.errors
        assert form.instance.documento == "11222333000181"

    def test_aceita_cnpj_alfanumerico(self):
        form = DadosCadastraisForm({**DADOS_PJ, "cnpj": "12.abc.345/01de-35"})

        assert form.is_valid(), form.errors
        assert form.instance.documento == "12ABC34501DE35"

    @pytest.mark.parametrize(
        "campo", ["cnpj", "razao_social", "nome_fantasia", "faturamento_anual"]
    )
    def test_campos_de_pj_obrigatorios(self, campo):
        form = DadosCadastraisForm({**DADOS_PJ, campo: ""})

        assert not form.is_valid()
        assert campo in form.errors

    @pytest.mark.parametrize("campo", ["tipo_empresa", "data_fundacao"])
    def test_campos_opcionais_de_pj(self, campo):
        form = DadosCadastraisForm({**DADOS_PJ, campo: ""})

        assert form.is_valid(), form.errors

    def test_nao_exige_data_de_nascimento(self):
        form = DadosCadastraisForm(DADOS_PJ)

        assert form.is_valid(), form.errors
        assert form.cleaned_data["data_nascimento"] is None

    def test_cnpj_invalido(self):
        form = DadosCadastraisForm({**DADOS_PJ, "cnpj": "11.222.333/0001-82"})

        assert not form.is_valid()
        assert form.errors["cnpj"] == ["CNPJ inválido."]

    def test_fundacao_no_futuro(self):
        amanha = (timezone.localdate() + timedelta(days=1)).isoformat()

        form = DadosCadastraisForm({**DADOS_PJ, "data_fundacao": amanha})

        assert not form.is_valid()
        assert "data_fundacao" in form.errors

    def test_preenche_cnpj_ao_editar(self):
        dados = DadosCadastraisFactory(
            tipo_pessoa="PJ", documento="11222333000181", razao_social="X"
        )

        form = DadosCadastraisForm(instance=dados)

        assert form.fields["cnpj"].initial == "11222333000181"


class TestFormSocioAdministrador:
    def test_valido(self):
        form = SocioAdministradorForm(DADOS_SOCIO)

        assert form.is_valid(), form.errors
        assert form.cleaned_data["cpf"] == "11144477735"

    def test_cpf_invalido(self):
        form = SocioAdministradorForm({**DADOS_SOCIO, "cpf": "111.444.777-36"})

        assert not form.is_valid()
        assert "cpf" in form.errors

    def test_menor_de_18_anos(self):
        form = SocioAdministradorForm(
            {**DADOS_SOCIO, "data_nascimento": anos_atras(17)}
        )

        assert not form.is_valid()
        assert "data_nascimento" in form.errors

    def test_exige_declaracao_de_representante_legal(self):
        dados = {**DADOS_SOCIO}
        del dados["representante_legal"]

        form = SocioAdministradorForm(dados)

        assert not form.is_valid()
        assert "representante_legal" in form.errors

    def test_nao_gera_atributo_required(self):
        """Os campos ficam escondidos para PF; `required` travaria o envio."""
        assert "required" not in str(SocioAdministradorForm()["nome"])


class TestNomeCompleto:
    """#30: o nome é o da conta, exigido na pessoa física e na jurídica."""

    @pytest.mark.parametrize("dados", [DADOS_PF, DADOS_PJ], ids=["PF", "PJ"])
    def test_obrigatorio_nos_dois_tipos(self, dados):
        form = DadosCadastraisForm({**dados, "nome_completo": ""})

        assert not form.is_valid()
        assert "nome_completo" in form.errors

    def test_exige_nome_e_sobrenome(self):
        form = DadosCadastraisForm({**DADOS_PF, "nome_completo": "Maria"})

        assert not form.is_valid()
        assert form.errors["nome_completo"] == [
            "Informe o nome completo, com nome e sobrenome."
        ]

    def test_vem_preenchido_com_o_nome_da_conta(self, logado, verificado):
        verificado.nome_completo = "Ana Souza"
        verificado.save()

        response = logado.get(URL)

        assert response.context["form"]["nome_completo"].value() == "Ana Souza"

    def test_fica_antes_do_tipo_de_pessoa(self, logado):
        html = logado.get(URL).text

        assert html.index('name="nome_completo"') < html.index('name="tipo_pessoa"')

    def test_ativar_pj_grava_o_nome_na_conta(self, logado, verificado):
        logado.post(
            URL,
            {
                **DADOS_PJ,
                **com_prefixo(DADOS_SOCIO),
                "nome_completo": "  Ana   Souza ",
            },
        )

        verificado.refresh_from_db()
        assert verificado.eh_produtor
        assert verificado.nome_completo == "Ana Souza"

    def test_dados_de_recebimento_grava_o_nome_na_conta(self, logado, verificado):
        logado.post(URL_RECEBIMENTO, {**DADOS_PF, "nome_completo": "Ana Souza"})

        verificado.refresh_from_db()
        assert verificado.nome_completo == "Ana Souza"

    def test_form_invalido_nao_troca_o_nome(self, logado, verificado):
        verificado.nome_completo = "Ana Souza"
        verificado.save()

        logado.post(URL, {**DADOS_PF, "nome_completo": "Outra Pessoa", "cpf": "123"})

        verificado.refresh_from_db()
        assert verificado.nome_completo == "Ana Souza"


class TestAcesso:
    def test_anonimo_vai_para_o_login(self, client):
        response = client.get(URL)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url.startswith(reverse("account_login"))

    def test_rota_nomeada(self):
        assert reverse("meu_perfil_vender") == URL


class TestEmailNaoVerificado:
    def test_pagina_pede_a_verificacao_sem_formulario(self, client, user):
        client.force_login(user)

        response = client.get(URL)

        assert response.status_code == HTTPStatus.OK
        assert "verifique seu e-mail primeiro" in response.text
        assert "data-dados-cadastrais" not in response.text

    def test_post_nao_ativa_o_produtor(self, client, user):
        client.force_login(user)

        response = client.post(URL, DADOS_PF)

        assert response.status_code == HTTPStatus.FOUND
        assert not Produtor.objects.exists()
        assert not DadosCadastrais.objects.exists()
        assert mensagens(response) == [
            ("danger", "Verifique seu e-mail antes de se cadastrar para vender.")
        ]


class TestAtivarPessoaFisica:
    def test_get_mostra_o_formulario(self, logado):
        response = logado.get(URL)

        assert response.status_code == HTTPStatus.OK
        assert "data-dados-cadastrais" in response.text
        assert "usuarios/js/quero_vender.js" in response.text

    def test_cria_dados_e_produtor(self, logado, verificado):
        response = logado.post(URL, DADOS_PF)

        assert response.status_code == HTTPStatus.FOUND
        # O produtor passa a editar os dados na área dele (#31).
        assert response.url == URL_DADOS_PRODUTOR
        dados = DadosCadastrais.objects.get(usuario=verificado)
        assert dados.tipo_pessoa == "PF"
        assert dados.documento == "52998224725"
        assert dados.renda_mensal == Decimal("5000.00")
        assert Produtor.objects.filter(usuario=verificado).exists()
        assert verificado.eh_produtor
        assert mensagens(response) == [("success", "Cadastro de produtor concluído.")]

    def test_ignora_o_socio_para_pf(self, logado, verificado):
        logado.post(URL, {**DADOS_PF, **com_prefixo({"nome": "X"})})

        assert not SocioAdministrador.objects.exists()

    def test_form_invalido_nao_ativa(self, logado):
        response = logado.post(URL, {**DADOS_PF, "cpf": "123"})

        assert response.status_code == HTTPStatus.OK
        assert not Produtor.objects.exists()
        assert mensagens(response) == [
            ("danger", "Corrija os erros indicados no formulário.")
        ]


class TestContaDeRecebimento:
    """#6: o produtor novo ganha a conta no gateway padrão, sem a qual os
    produtos dele não ficam à venda."""

    def test_ativar_cria_a_conta_no_gateway_padrao(
        self, logado, verificado, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            logado.post(URL, DADOS_PF)

        conta = ContaRecebimento.objects.get(usuario=verificado)
        assert conta.provedor == "falso"
        assert conta.situacao == "pendente"

    def test_editar_nao_cria_de_novo(
        self, logado, verificado, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            logado.post(URL, DADOS_PF)
        with django_capture_on_commit_callbacks() as callbacks:
            logado.post(URL, {**DADOS_PF, "ocupacao": "Médica"})

        assert callbacks == []
        assert ContaRecebimento.objects.filter(usuario=verificado).count() == 1

    def test_sem_gateway_padrao_nao_agenda(
        self, logado, verificado, django_capture_on_commit_callbacks
    ):
        ConfiguracaoPagamentos.objects.update_or_create(
            pk=1, defaults={"gateway_padrao": ""}
        )

        with django_capture_on_commit_callbacks(execute=True):
            logado.post(URL, DADOS_PF)

        assert Produtor.objects.filter(usuario=verificado).exists()
        assert not ContaRecebimento.objects.exists()


class TestAtivarPessoaJuridica:
    def test_cria_dados_socio_e_produtor(self, logado, verificado):
        response = logado.post(URL, {**DADOS_PJ, **com_prefixo(DADOS_SOCIO)})

        assert response.status_code == HTTPStatus.FOUND
        dados = DadosCadastrais.objects.get(usuario=verificado)
        assert dados.pessoa_juridica
        assert dados.documento == "11222333000181"
        assert dados.socio_administrador.cpf == "11144477735"
        assert dados.socio_administrador.representante_legal
        assert Produtor.objects.filter(usuario=verificado).exists()

    def test_exige_o_socio(self, logado):
        response = logado.post(URL, DADOS_PJ)

        assert response.status_code == HTTPStatus.OK
        assert response.context["socio_form"].errors
        assert not Produtor.objects.exists()
        assert not DadosCadastrais.objects.exists()

    def test_mostra_erros_dos_dois_formularios(self, logado):
        response = logado.post(
            URL, {**DADOS_PJ, "cnpj": "1", **com_prefixo({**DADOS_SOCIO, "cpf": "1"})}
        )

        assert "cnpj" in response.context["form"].errors
        assert "cpf" in response.context["socio_form"].errors


class TestEditar:
    """O produtor edita os dados em /produtor/dados/, na área dele (#31)."""

    @pytest.fixture
    def produtor(self, verificado):
        DadosCadastraisFactory(usuario=verificado, documento="52998224725")
        ProdutorFactory(usuario=verificado)
        return verificado

    def test_get_traz_os_dados_preenchidos(self, logado, produtor):
        response = logado.get(URL_DADOS_PRODUTOR)

        assert response.context["form"].instance.usuario == produtor
        assert response.context["eh_produtor"]
        assert "Dados de produtor" in response.text
        assert "usuarios/produtor_base.html" in [t.name for t in response.templates]
        assert f'action="{URL_DADOS_PRODUTOR}"' in response.text

    def test_quero_vender_leva_o_produtor_para_os_dados(self, logado, produtor):
        response = logado.get(URL)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == URL_DADOS_PRODUTOR

    def test_quem_nao_e_produtor_vai_para_quero_vender(self, logado):
        response = logado.get(URL_DADOS_PRODUTOR)

        assert response.url == URL

    def test_rota_nomeada(self):
        assert reverse("produtor_dados:dados") == URL_DADOS_PRODUTOR

    def test_atualiza_sem_duplicar(self, logado, produtor):
        response = logado.post(URL_DADOS_PRODUTOR, {**DADOS_PF, "ocupacao": "Designer"})

        assert DadosCadastrais.objects.get(usuario=produtor).ocupacao == "Designer"
        assert Produtor.objects.filter(usuario=produtor).count() == 1
        assert mensagens(response) == [("success", "Dados de produtor atualizados.")]

    def test_de_pf_para_pj_e_de_volta(self, logado, produtor):
        logado.post(URL_DADOS_PRODUTOR, {**DADOS_PJ, **com_prefixo(DADOS_SOCIO)})
        dados = DadosCadastrais.objects.get(usuario=produtor)
        assert dados.pessoa_juridica
        assert dados.data_nascimento is None
        assert SocioAdministrador.objects.filter(dados_cadastrais=dados).exists()

        logado.post(URL_DADOS_PRODUTOR, DADOS_PF)

        dados.refresh_from_db()
        assert not dados.pessoa_juridica
        assert dados.razao_social == ""
        assert dados.faturamento_anual is None
        assert not SocioAdministrador.objects.exists()

    def test_cpf_de_outro_usuario(self, logado, produtor):
        DadosCadastraisFactory(usuario=UsuarioFactory(), documento="11144477735")

        response = logado.post(
            URL_DADOS_PRODUTOR, {**DADOS_PF, "cpf": "111.444.777-35"}
        )

        assert "já está cadastrado" in response.context["form"].errors["cpf"][0]


class TestDadosDeRecebimento:
    """#10: o afiliado informa os dados cadastrais e ganha a conta no
    gateway, sem virar produtor. Na Área do afiliado desde a #31."""

    def test_rota_nomeada(self):
        assert reverse("afiliados:recebimento") == URL_RECEBIMENTO

    def test_endereco_antigo_redireciona_com_o_next(self, logado):
        response = logado.get("/meu-perfil/recebimento/?next=/afiliados/")

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{URL_RECEBIMENTO}?next=/afiliados/"

    def test_get_mostra_o_formulario_de_recebimento(self, logado):
        response = logado.get(URL_RECEBIMENTO)

        assert response.status_code == HTTPStatus.OK
        assert "Dados de recebimento" in response.text
        assert "comissões de afiliado" in response.text
        assert f'action="{URL_RECEBIMENTO}"' in response.text
        assert "afiliados/afiliado_base.html" in [t.name for t in response.templates]

    def test_salva_os_dados_e_cria_a_conta_sem_ativar_o_produtor(
        self, logado, verificado, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = logado.post(URL_RECEBIMENTO, DADOS_PF)

        assert response.url == URL_RECEBIMENTO
        assert DadosCadastrais.objects.filter(usuario=verificado).exists()
        assert not Produtor.objects.exists()
        assert ContaRecebimento.objects.get(usuario=verificado).provedor == "falso"
        assert mensagens(response) == [("success", "Dados de recebimento salvos.")]

    def test_volta_para_o_next_do_proprio_site(self, logado):
        response = logado.post(f"{URL_RECEBIMENTO}?next=/afiliados/", DADOS_PF)

        assert response.url == "/afiliados/"

    def test_ignora_next_de_outro_site(self, logado):
        response = logado.post(
            f"{URL_RECEBIMENTO}?next=https://golpe.example/", DADOS_PF
        )

        assert response.url == URL_RECEBIMENTO

    def test_email_nao_verificado_nao_salva(self, client, user):
        client.force_login(user)

        response = client.post(URL_RECEBIMENTO, DADOS_PF)

        assert not DadosCadastrais.objects.exists()
        assert mensagens(response) == [
            (
                "danger",
                "Verifique seu e-mail antes de informar os dados de recebimento.",
            )
        ]

    def test_produtor_edita_na_area_dele(self, logado, verificado):
        ProdutorFactory(usuario=verificado)

        response = logado.get(URL_RECEBIMENTO)

        assert response.url == URL_DADOS_PRODUTOR

    def test_afiliado_que_vira_produtor_nao_cria_outra_conta(
        self, logado, verificado, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            logado.post(URL_RECEBIMENTO, DADOS_PF)
        with django_capture_on_commit_callbacks() as callbacks:
            response = logado.post(URL, DADOS_PF)

        assert callbacks == []
        assert Produtor.objects.filter(usuario=verificado).exists()
        assert ContaRecebimento.objects.filter(usuario=verificado).count() == 1
        assert mensagens(response)[-1] == ("success", "Cadastro de produtor concluído.")
