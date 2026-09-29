from __future__ import annotations

from django.test import RequestFactory

from gnp_lms.core.middleware import TrustTraefikXForwardedForMiddleware


class TestTrustTraefikXForwardedForMiddleware:
    def test_usa_o_primeiro_ip_da_lista_de_x_forwarded_for(self):
        request = RequestFactory().get(
            "/",
            REMOTE_ADDR="10.0.0.1",
            HTTP_X_FORWARDED_FOR="203.0.113.5, 10.0.0.1",
        )
        middleware = TrustTraefikXForwardedForMiddleware(lambda r: r)

        middleware(request)

        assert request.META["REMOTE_ADDR"] == "203.0.113.5"

    def test_sem_o_cabecalho_mantem_remote_addr_original(self):
        request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1")
        middleware = TrustTraefikXForwardedForMiddleware(lambda r: r)

        middleware(request)

        assert request.META["REMOTE_ADDR"] == "10.0.0.1"
