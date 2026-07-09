from django.urls import path

from .views import usuario_detail_view
from .views import usuario_redirect_view
from .views import usuario_update_view

app_name = "usuarios"
urlpatterns = [
    path("~redirect/", view=usuario_redirect_view, name="redirect"),
    path("~update/", view=usuario_update_view, name="update"),
    path("<int:pk>/", view=usuario_detail_view, name="detail"),
]
