from gnp_lms.vendas.models import Carrinho


def carrinho(request):
    """Expõe o carrinho atual (se já existir) para o mini-carrinho em modal
    de base.html, disponível em toda página.

    Deliberadamente não cria um Carrinho aqui: isso é feito só quando o
    usuário efetivamente adiciona um item (CarrinhoMixin.get_carrinho).
    Um context processor roda em toda renderização de template — inclusive
    para quem só está navegando sem intenção de comprar — então criar linhas
    aqui encheria a tabela de carrinhos vazios sem nenhum item.
    """
    carrinho_id = request.session.get("carrinho_id")
    if not carrinho_id:
        return {"carrinho_atual": None}
    return {"carrinho_atual": Carrinho.objects.filter(pk=carrinho_id).first()}
