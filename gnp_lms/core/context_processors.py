from gnp_lms.core.models import ConfiguracaoSistema


def sistema(request):
    """Expõe o nome do sistema para o título e a navbar de base.html."""
    return {"nome_sistema": ConfiguracaoSistema.carregar().nome_sistema}
