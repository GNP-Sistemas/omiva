"""Issue #3: dígitos verificadores de CPF e CNPJ (inclusive o alfanumérico)."""

import pytest
from django.core.exceptions import ValidationError

from omiva.usuarios.validadores import cnpj_valido
from omiva.usuarios.validadores import cpf_valido
from omiva.usuarios.validadores import nome_completo_valido
from omiva.usuarios.validadores import normalizar_documento
from omiva.usuarios.validadores import validar_cnpj
from omiva.usuarios.validadores import validar_cpf
from omiva.usuarios.validadores import validar_nome_completo


class TestNormalizarDocumento:
    def test_tira_pontuacao_e_espacos(self):
        assert normalizar_documento(" 529.982.247-25 ") == "52998224725"

    def test_passa_letras_para_maiusculas(self):
        assert normalizar_documento("12.abc.345/01de-35") == "12ABC34501DE35"


class TestCpf:
    @pytest.mark.parametrize("cpf", ["52998224725", "529.982.247-25", "11144477735"])
    def test_valido(self, cpf):
        assert cpf_valido(cpf)

    @pytest.mark.parametrize(
        "cpf",
        [
            "52998224724",  # segundo dígito errado
            "52998224715",  # primeiro dígito errado
            "11111111111",  # todos iguais
            "5299822472",  # curto
            "529982247250",  # longo
            "5299822472A",  # letra
            "",
        ],
    )
    def test_invalido(self, cpf):
        assert not cpf_valido(cpf)

    def test_validar_levanta_erro(self):
        with pytest.raises(ValidationError):
            validar_cpf("52998224724")


class TestCnpj:
    @pytest.mark.parametrize(
        "cnpj",
        [
            "11222333000181",
            "11.222.333/0001-81",
            # Exemplo da Receita Federal para o CNPJ alfanumérico.
            "12ABC34501DE35",
            "12.ABC.345/01DE-35",
            "12.abc.345/01de-35",
        ],
    )
    def test_valido(self, cnpj):
        assert cnpj_valido(cnpj)

    @pytest.mark.parametrize(
        "cnpj",
        [
            "11222333000182",  # segundo dígito errado
            "11222333000191",  # primeiro dígito errado
            "12ABC34501DE36",
            "12ABC34501DEA5",  # dígito verificador com letra
            "00000000000000",
            "AAAAAAAAAAAAAA",
            "1122233300018",
            "",
        ],
    )
    def test_invalido(self, cnpj):
        assert not cnpj_valido(cnpj)

    def test_validar_levanta_erro(self):
        with pytest.raises(ValidationError):
            validar_cnpj("11222333000182")


class TestNomeCompleto:
    """#30: nome e sobrenome, cada palavra com uma letra ao menos, sem
    números."""

    @pytest.mark.parametrize(
        "nome",
        ["Ana Souza", "  ana   souza ", "Ana S", "Maria da Silva", "João D'Ávila"],
    )
    def test_validos(self, nome):
        assert nome_completo_valido(nome)
        validar_nome_completo(nome)

    @pytest.mark.parametrize(
        "nome", ["", "   ", "Ana", "Ana 2", "Ana Souza 3º", "Ana -", "R2 D2"]
    )
    def test_invalidos(self, nome):
        assert not nome_completo_valido(nome)
        with pytest.raises(ValidationError) as erro:
            validar_nome_completo(nome)
        assert erro.value.code == "nome_completo_invalido"
