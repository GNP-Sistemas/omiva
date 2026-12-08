from django.urls import path

from omiva.afiliados.views import LinkView

# Montado em /a/ (config/urls.py): o link curto de divulgação.
app_name = "afiliados_link"
urlpatterns = [
    path("<slug:codigo>/", LinkView.as_view(), name="link"),
]
