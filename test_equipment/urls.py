from django.urls import path

from . import views

app_name = "test_equipment"
urlpatterns = [
    path("", views.IndexView.as_view(), name="index"),
    path("group/", views.GroupView.as_view(), name="group"),
    path("upload", views.UploadView.as_view(), name="upload"),
    path("device/<int:pk>/fetch", views.FetchView.as_view(), name="fetch"),
    path("run/<int:pk>/", views.RunView.as_view(), name="run"),
    path("result/<int:pk>/settle", views.SettleView.as_view(), name="settle"),
    path("device/<int:pk>/sync", views.SyncView.as_view(), name="sync"),
    path("sync/<int:pk>/", views.SyncRunView.as_view(), name="sync_run"),
    path("device/<int:pk>/profiles/", views.ProfilesView.as_view(), name="profiles"),
    path("device/<int:pk>/profiles/<int:item>/", views.ProfileView.as_view(), name="profile"),
]
