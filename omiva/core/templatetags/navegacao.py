from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def area_atual(context) -> str | None:
    """A área do site da página atual, para destacar o link do menu do topo
    (#31): "produtor" (namespaces `produtor*`), "afiliado" (`afiliados`) ou
    "quero_vender". None fora delas."""
    match = context["request"].resolver_match
    if match is None:
        return None
    if match.view_name == "meu_perfil_vender":
        return "quero_vender"
    namespace = match.namespace or ""
    if namespace.startswith("produtor"):
        return "produtor"
    if namespace == "afiliados":
        return "afiliado"
    return None
