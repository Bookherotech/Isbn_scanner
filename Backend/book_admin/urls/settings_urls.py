from django.urls import path

from book_admin.views import GenreListView, GenreManageDetailView, GenreManageView, SettingsView

urlpatterns = [
    path('settings/', SettingsView.as_view(), name='settings'),
    path('genres/', GenreListView.as_view(), name='genres'),
    path('genres/manage/', GenreManageView.as_view(), name='genre-manage'),
    path('genres/manage/<int:pk>/', GenreManageDetailView.as_view(), name='genre-manage-detail'),
]
