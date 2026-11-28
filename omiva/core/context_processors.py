from omiva.core.models import ConfiguracaoSistema


def sistema(request):
    """Expõe as configurações do sistema (nome, cor e textos) para
    base.html e os layouts que o estendem."""
    return {"sistema": ConfiguracaoSistema.carregar()}
