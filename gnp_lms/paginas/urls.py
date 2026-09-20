from django.urls import path
from gnp_lms.paginas.views import HomePageView

app_name = "paginas"
urlpatterns = [
    path("", HomePageView.as_view(), name="home"),
]
