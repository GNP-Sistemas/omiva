"""Validação do nome completo e de CPF e CNPJ (dígitos verificadores).

O CNPJ aceita o formato alfanumérico da IN RFB 2.229/2024 (emitido desde
julho de 2026): as 12 primeiras posições podem ter letras, os 2 dígitos
verificadores continuam numéricos, e cada caractere vale o código ASCII
menos 48 no cálculo do módulo 11. Um CNPJ só com números dá o mesmo
resultado no cálculo antigo e no novo.
"""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

PESOS_CNPJ = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
_PONTUACAO = re.compile(r"[.\-/\s]")
_FORMATO_CNPJ = re.compile(r"^[0-9A-Z]{12}[0-9]{2}$")


def normalizar_documento(valor: str) -> str:
    """Tira pontuação e espaços e passa as letras para maiúsculas."""
    return _PONTUACAO.sub("", valor or "").upper()


def _digito_modulo_11(valores: list[int], pesos: tuple[int, ...]) -> int:
    resto = sum(v * p for v, p in zip(valores, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto  # noqa: PLR2004


def cpf_valido(valor: str) -> bool:
    cpf = normalizar_documento(valor)
    if not re.fullmatch(r"\d{11}", cpf) or len(set(cpf)) == 1:
        return False
    numeros = [int(c) for c in cpf]
    for posicao in (9, 10):
        pesos = tuple(range(posicao + 1, 1, -1))
        if _digito_modulo_11(numeros[:posicao], pesos) != numeros[posicao]:
            return False
    return True


def cnpj_valido(valor: str) -> bool:
    cnpj = normalizar_documento(valor)
    if not _FORMATO_CNPJ.fullmatch(cnpj) or len(set(cnpj)) == 1:
        return False
    valores = [ord(c) - 48 for c in cnpj]
    for posicao in (12, 13):
        pesos = PESOS_CNPJ[-posicao:]
        if _digito_modulo_11(valores[:posicao], pesos) != valores[posicao]:
            return False
    return True


def validar_cpf(valor: str) -> None:
    if not cpf_valido(valor):
        raise ValidationError(_("CPF inválido."), code="cpf_invalido")


def validar_cnpj(valor: str) -> None:
    if not cnpj_valido(valor):
        raise ValidationError(_("CNPJ inválido."), code="cnpj_invalido")


def normalizar_nome(valor: str) -> str:
    """Tira os espaços das pontas e junta os repetidos."""
    return " ".join((valor or "").split())


def nome_completo_valido(valor: str) -> bool:
    """Nome e sobrenome (#30): pelo menos duas palavras, cada uma com uma
    letra ao menos, e nenhum número."""
    palavras = normalizar_nome(valor).split()
    return (
        len(palavras) >= 2  # noqa: PLR2004
        and all(any(c.isalpha() for c in p) for p in palavras)
        and not any(c.isdigit() for c in valor)
    )


def validar_nome_completo(valor: str) -> None:
    if not nome_completo_valido(valor):
        raise ValidationError(
            _("Informe o nome completo, com nome e sobrenome."),
            code="nome_completo_invalido",
        )
