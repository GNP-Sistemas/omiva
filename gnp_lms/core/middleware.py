from django.shortcuts import render
from django_ratelimit.exceptions import Ratelimited


class TrustTraefikXForwardedForMiddleware:
    """Copia o primeiro IP de X-Forwarded-For para REMOTE_ADDR.

    Só é ligado em produção (ver config/settings/production.py), onde o
    serviço django não publica porta nenhuma no host — o Traefik é o único
    jeito de alcançá-lo (ver docker-compose.production.yml). Como todo
    tráfego já passa obrigatoriamente por ali, o cabeçalho pode ser confiado
    sem checagem extra de IP de origem, mesma lógica já aplicada a
    SECURE_PROXY_SSL_HEADER. Sem isso, REMOTE_ADDR seria sempre o IP do
    Traefik e o rate limit por IP (ex.: CarrinhoCupomAplicarView) cairia no
    mesmo balde para todo mundo.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
        if forwarded_for:
            request.META["REMOTE_ADDR"] = forwarded_for.split(",")[0].strip()
        return self.get_response(request)


class RatelimitedMiddleware:
    """Converte Ratelimited (levantada pelas views com @ratelimit quando o
    limite estoura) numa página 429 amigável.

    Necessário porque Ratelimited é subclasse de PermissionDenied: sem isso,
    o handler padrão do Django devolveria um 403 sem nenhuma explicação de
    que era rate limit.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, Ratelimited):
            return render(request, "429.html", status=429)
        return None
