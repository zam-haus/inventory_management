from django.urls import path

from . import views

app_name = "test_equipment"
urlpatterns = [
    path("", views.IndexView.as_view(), name="index"),
    path("upload", views.UploadView.as_view(), name="upload"),
    path("device/<int:pk>/fetch", views.FetchView.as_view(), name="fetch"),
    path("run/<int:pk>/", views.RunView.as_view(), name="run"),
    path("result/<int:pk>/settle", views.SettleView.as_view(), name="settle"),
]
