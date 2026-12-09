from django import template
from django.utils.formats import number_format

from omiva.financeiro.rateio import de_centavos

register = template.Library()


def formatar_reais(centavos: int) -> str:
    """Centavos em reais no formato brasileiro: 123456 → "R$ 1.234,56" e
    -500 → "-R$ 5,00"."""
    valor = number_format(abs(de_centavos(centavos)), 2, force_grouping=True)
    return f"-R$ {valor}" if centavos < 0 else f"R$ {valor}"


@register.filter
def reais(centavos):
    """`{{ centavos|reais }}`; vazio fica vazio."""
    if centavos in (None, ""):
        return ""
    return formatar_reais(int(centavos))
