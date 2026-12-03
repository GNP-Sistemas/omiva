"""Ordem de módulos no curso e de aulas no módulo, ajustada pelas setas da
área do produtor."""

from django.db import transaction
from django.db.models import Max

SUBIR = "subir"
DESCER = "descer"


def proxima_ordem(irmaos):
    """Ordem para um item novo, depois de todos os `irmaos` (queryset)."""
    maior = irmaos.aggregate(maior=Max("ordem"))["maior"]
    return 0 if maior is None else maior + 1


def mover(item, irmaos, direcao):
    """Troca `item` de lugar com o vizinho de cima ou de baixo em `irmaos`
    (queryset na ordem de exibição, incluindo o próprio item) e renumera o
    grupo de 0 em diante, o que também desfaz ordens repetidas. Devolve se
    algo mudou (o primeiro não sobe, o último não desce)."""
    with transaction.atomic():
        itens = list(irmaos.select_for_update())
        posicao = next(i for i, outro in enumerate(itens) if outro.pk == item.pk)
        alvo = posicao - 1 if direcao == SUBIR else posicao + 1
        if direcao not in (SUBIR, DESCER) or not 0 <= alvo < len(itens):
            return False
        itens[posicao], itens[alvo] = itens[alvo], itens[posicao]
        for ordem, outro in enumerate(itens):
            outro.ordem = ordem
        type(item).objects.bulk_update(itens, ["ordem"])
    return True
