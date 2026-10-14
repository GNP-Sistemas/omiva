from django.urls import path

from gnp_lms.paginas.views import CatalogoSugestoesView
from gnp_lms.paginas.views import CatalogoView
from gnp_lms.paginas.views import HomePageView

app_name = "paginas"
urlpatterns = [
    path("", HomePageView.as_view(), name="home"),
    path("catalogo/", CatalogoView.as_view(), name="catalogo"),
    path(
        "catalogo/sugestoes/",
        CatalogoSugestoesView.as_view(),
        name="catalogo_sugestoes",
    ),
]
