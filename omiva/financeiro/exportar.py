"""CSV dos painéis (#11), para abrir direto no Excel em pt-BR: UTF-8 com
BOM, `;` como separador e vírgula decimal."""

import csv
from collections.abc import Iterable
from datetime import datetime

from django.http import HttpResponse
from django.utils import timezone

from omiva.financeiro.rateio import de_centavos

# Uma célula de texto que começa com um destes vira fórmula no Excel
# (injeção de CSV): o nome do comprador ou do produto vem de fora.
_INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def texto(valor) -> str:
    valor = "" if valor is None else str(valor)
    return f"'{valor}" if valor.startswith(_INICIO_DE_FORMULA) else valor


def valor(centavos: int) -> str:
    """123456 → "1234,56"."""
    return str(de_centavos(centavos)).replace(".", ",")


def data_hora(quando: datetime | None) -> str:
    return timezone.localtime(quando).strftime("%d/%m/%Y %H:%M") if quando else ""


def resposta_csv(
    nome_arquivo: str, cabecalho: list[str], linhas: Iterable[list[str]]
) -> HttpResponse:
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{nome_arquivo}"'
    response.write("﻿")
    escritor = csv.writer(response, delimiter=";")
    escritor.writerow(cabecalho)
    escritor.writerows(linhas)
    return response
